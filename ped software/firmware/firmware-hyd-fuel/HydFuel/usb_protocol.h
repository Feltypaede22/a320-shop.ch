#pragma once
#include <stdbool.h>

void protocol_init(void);
void protocol_poll(void);
void protocol_send_ready(void);
void protocol_send_ident(void);
void protocol_send_button(const char *name, bool pressed);
