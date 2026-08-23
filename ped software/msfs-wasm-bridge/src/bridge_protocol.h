#pragma once

#include <cstddef>

namespace fcp {

constexpr const char* BRIDGE_REQUEST_EVENT = "FCP_BRIDGE_REQ";
constexpr const char* BRIDGE_RESPONSE_EVENT = "FCP_BRIDGE_RSP";
constexpr const char* BRIDGE_PUSH_EVENT = "FCP_BRIDGE_PUSH";

bool handle_bridge_request(const char* request, std::size_t request_size, char* response, std::size_t response_capacity);
void tick_lvar_push(char* push_buffer, std::size_t push_capacity, bool* has_push);

}  // namespace fcp
