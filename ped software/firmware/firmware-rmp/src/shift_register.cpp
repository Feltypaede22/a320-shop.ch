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
    // Wie RMP.ino shiftOutLEDs — direkte Bits, keine Invertierung
    digitalWrite(latch_pin_, LOW);
    shiftOut(data_pin_, clock_pin_, MSBFIRST, static_cast<uint8_t>((value >> 8) & 0xFF));
    shiftOut(data_pin_, clock_pin_, MSBFIRST, static_cast<uint8_t>(value & 0xFF));
    digitalWrite(latch_pin_, HIGH);
}

InputShiftRegister::InputShiftRegister(uint8_t latch, uint8_t clock, uint8_t data, uint8_t bits)
    : latch_pin_(latch), clock_pin_(clock), data_pin_(data), num_bits_(bits) {}

void InputShiftRegister::begin() {
    pinMode(latch_pin_, OUTPUT);
    pinMode(clock_pin_, OUTPUT);
    pinMode(data_pin_, INPUT_PULLUP);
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
    uint8_t in1 = ~raw1;
    uint8_t in2 = ~raw2;

    digitalWrite(latch_pin_, LOW);
    delayMicroseconds(20);
    digitalWrite(latch_pin_, HIGH);
    delayMicroseconds(20);
    for (uint8_t i = 0; i < 16; i++) {
        digitalWrite(clock_pin_, LOW);
        delayMicroseconds(5);
        digitalWrite(clock_pin_, HIGH);
        delayMicroseconds(5);
    }

    if (num_bits_ <= 8) {
        return in1;
    }
    return (static_cast<uint32_t>(in2) << 8) | in1;
}
