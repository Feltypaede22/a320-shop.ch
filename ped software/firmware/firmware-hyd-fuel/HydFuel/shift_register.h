#pragma once
#include <stdint.h>
#include <stdbool.h>

void shift_register_init(void);
void shift_register_set_bit(uint8_t bit, bool value);
void shift_register_set_byte(uint8_t module_index, uint8_t value);
void shift_register_apply_mask(uint32_t mask);
bool shift_register_get_bit(uint8_t bit);
void shift_register_flush(void);
