#pragma once
#include <Arduino.h>
#include <EEPROM.h>

// Minimal EEPROM v3 serial block (compatible with RMP/ACP layout).
// base_addr: start of magic/version/reg/pcb/sn/checksum block (8+8+9+1 bytes after header).

inline void eeprom_sn_generate(char *out, size_t out_len) {
  if (out_len < 9) return;
  randomSeed(analogRead(A0) + analogRead(A1) + micros());
  const char hex[] = "0123456789ABCDEF";
  for (int i = 0; i < 8; i++) out[i] = hex[random(0, 16)];
  out[8] = 0;
}

inline uint8_t eeprom_sn_checksum(uint8_t version, const char *reg8, const char *pcb8, const char *sn9) {
  uint16_t sum = version;
  for (int i = 0; i < 8; i++) sum += (uint8_t)reg8[i];
  for (int i = 0; i < 8; i++) sum += (uint8_t)pcb8[i];
  for (int i = 0; i < 9; i++) sum += (uint8_t)sn9[i];
  return (uint8_t)(sum & 0xFF);
}

inline void eeprom_sn_save(int base_addr, const char *prefix, char *serial_out) {
  char regbuf[8] = {' ', ' ', ' ', ' ', ' ', ' ', ' ', ' '};
  char pcbbuf[8] = {' ', ' ', ' ', ' ', ' ', ' ', ' ', ' '};
  char snbuf[9];
  int sl = (int)strlen(serial_out);
  for (int i = 0; i < 8; i++) snbuf[i] = (i < sl) ? serial_out[i] : ' ';
  snbuf[8] = 0;
  const uint16_t magic = 0xA55A;
  const uint8_t ver = 3;
  EEPROM.update(base_addr + 0, (uint8_t)(magic & 0xFF));
  EEPROM.update(base_addr + 1, (uint8_t)((magic >> 8) & 0xFF));
  EEPROM.update(base_addr + 2, ver);
  for (int i = 0; i < 8; i++) EEPROM.update(base_addr + 3 + i, (uint8_t)regbuf[i]);
  for (int i = 0; i < 8; i++) EEPROM.update(base_addr + 11 + i, (uint8_t)pcbbuf[i]);
  for (int i = 0; i < 9; i++) EEPROM.update(base_addr + 19 + i, (uint8_t)snbuf[i]);
  EEPROM.update(base_addr + 28, eeprom_sn_checksum(ver, regbuf, pcbbuf, snbuf));
  (void)prefix;
}

inline void eeprom_sn_load(int base_addr, const char *prefix, char *serial_out, size_t out_len) {
  if (out_len < 9) return;
  serial_out[0] = 0;
  const uint16_t magic = (uint16_t)EEPROM.read(base_addr) | ((uint16_t)EEPROM.read(base_addr + 1) << 8);
  if (magic != 0xA55A) {
    eeprom_sn_generate(serial_out, out_len);
    eeprom_sn_save(base_addr, prefix, serial_out);
    return;
  }
  uint8_t ver = EEPROM.read(base_addr + 2);
  char regbuf[9], pcbbuf[9], snbuf[10];
  for (int i = 0; i < 8; i++) regbuf[i] = (char)EEPROM.read(base_addr + 3 + i);
  for (int i = 0; i < 8; i++) pcbbuf[i] = (char)EEPROM.read(base_addr + 11 + i);
  regbuf[8] = 0;
  pcbbuf[8] = 0;
  if (ver != 3) {
    eeprom_sn_generate(serial_out, out_len);
    eeprom_sn_save(base_addr, prefix, serial_out);
    return;
  }
  for (int i = 0; i < 9; i++) snbuf[i] = (char)EEPROM.read(base_addr + 19 + i);
  snbuf[9] = 0;
  if (EEPROM.read(base_addr + 28) != eeprom_sn_checksum(ver, regbuf, pcbbuf, snbuf)) {
    eeprom_sn_generate(serial_out, out_len);
    eeprom_sn_save(base_addr, prefix, serial_out);
    return;
  }
  int si = 0;
  for (int i = 0; i < 8; i++) {
    if (snbuf[i] != 0 && snbuf[i] != ' ') serial_out[si++] = snbuf[i];
  }
  serial_out[si] = 0;
  if (si == 0) {
    eeprom_sn_generate(serial_out, out_len);
    eeprom_sn_save(base_addr, prefix, serial_out);
  }
  (void)prefix;
}

inline void eeprom_sn_append_ident(const char *prefix, const char *serial) {
  if (serial && serial[0]) {
    Serial.print(F(", SN:"));
    Serial.print(prefix);
    Serial.print(serial);
  }
}
