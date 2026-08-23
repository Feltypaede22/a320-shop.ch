#include "bridge_protocol.h"

#include <MSFS/MSFS.h>
#include <MSFS/MSFS_CommBus.h>

#include <cstring>

namespace {

constexpr int kPushBufferSize = 4096;
char g_push_buffer[kPushBufferSize];

void on_bridge_request(const char* buffer, unsigned int buffer_size, void* /*context*/) {
    if (!buffer || buffer_size == 0) {
        return;
    }
    char response_buffer[kPushBufferSize];
    response_buffer[0] = '\0';
    if (!fcp::handle_bridge_request(buffer, buffer_size, response_buffer, sizeof(response_buffer))) {
        return;
    }
    const auto response_size = static_cast<unsigned int>(std::strlen(response_buffer));
    if (response_size == 0) {
        return;
    }
    fsCommBusCall(
        fcp::BRIDGE_RESPONSE_EVENT,
        response_buffer,
        response_size,
        FsCommBusBroadcast_SimConnect);
}

}  // namespace

extern "C" MSFS_CALLBACK void module_init(void) {
    fsCommBusRegister(fcp::BRIDGE_REQUEST_EVENT, on_bridge_request, nullptr);
}

extern "C" MSFS_CALLBACK void module_deinit(void) {
    fsCommBusUnregisterAll();
}

extern "C" MSFS_CALLBACK void Update_Standby(float /*elapsed_time*/) {
    bool has_push = false;
    g_push_buffer[0] = '\0';
    fcp::tick_lvar_push(g_push_buffer, sizeof(g_push_buffer), &has_push);
    if (!has_push) {
        return;
    }
    const auto push_size = static_cast<unsigned int>(std::strlen(g_push_buffer));
    if (push_size == 0) {
        return;
    }
    fsCommBusCall(
        fcp::BRIDGE_PUSH_EVENT,
        g_push_buffer,
        push_size,
        FsCommBusBroadcast_SimConnect);
}
