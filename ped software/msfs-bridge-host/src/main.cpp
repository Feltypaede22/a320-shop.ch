#define WIN32_LEAN_AND_MEAN
#include <winsock2.h>
#include <ws2tcpip.h>
#include <windows.h>

#include <SimConnect.h>

#include <cstdio>
#include <cstring>
#include <string>

#pragma comment(lib, "ws2_32.lib")

namespace {

constexpr int kDefaultPort = 28765;
constexpr DWORD kClientEvent = 1;
constexpr DWORD kCommBusEvent = 2;
constexpr char kRequestEventName[] = "FCP_BRIDGE_REQ";
constexpr char kResponseEventName[] = "FCP_BRIDGE_RSP";

HANDLE g_simconnect = nullptr;
SOCKET g_client_socket = INVALID_SOCKET;
std::string g_pending_line;

void log_message(const char* message) {
    std::printf("[fcp-bridge-host] %s\n", message);
}

bool send_to_client(const char* data, int length) {
    if (g_client_socket == INVALID_SOCKET || !data || length <= 0) {
        return false;
    }
    int sent = 0;
    while (sent < length) {
        const int chunk = send(g_client_socket, data + sent, length - sent, 0);
        if (chunk <= 0) {
            return false;
        }
        sent += chunk;
    }
    send(g_client_socket, "\n", 1, 0);
    return true;
}

void close_client_socket() {
    if (g_client_socket != INVALID_SOCKET) {
        closesocket(g_client_socket);
        g_client_socket = INVALID_SOCKET;
    }
    g_pending_line.clear();
}

void dispatch_client_line(const std::string& line) {
    if (!g_simconnect || line.empty()) {
        return;
    }
    HRESULT hr = SimConnect_CallCommBusEvent(
        g_simconnect,
        kRequestEventName,
        SIMCONNECT_COMM_BUS_BROADCAST_TO_WASM,
        static_cast<DWORD>(line.size()),
        line.c_str());
    if (FAILED(hr)) {
        log_message("SimConnect_CallCommBusEvent failed.");
        const char* error = "{\"ok\":0,\"error\":\"commbus_call_failed\"}";
        send_to_client(error, static_cast<int>(std::strlen(error)));
    }
}

void handle_client_data() {
    char buffer[1024];
    while (true) {
        const int received = recv(g_client_socket, buffer, sizeof(buffer), 0);
        if (received <= 0) {
            close_client_socket();
            return;
        }
        g_pending_line.append(buffer, buffer + received);
        std::size_t newline_pos = g_pending_line.find('\n');
        while (newline_pos != std::string::npos) {
            std::string line = g_pending_line.substr(0, newline_pos);
            g_pending_line.erase(0, newline_pos + 1);
            while (!line.empty() && (line.back() == '\r' || line.back() == '\n')) {
                line.pop_back();
            }
            dispatch_client_line(line);
            newline_pos = g_pending_line.find('\n');
        }
    }
}

void process_simconnect_messages() {
    if (!g_simconnect) {
        return;
    }
    while (true) {
        SIMCONNECT_RECV* packet = nullptr;
        DWORD bytes_received = 0;
        const HRESULT hr = SimConnect_GetNextDispatch(g_simconnect, &packet, &bytes_received);
        if (hr == E_FAIL) {
            break;
        }
        if (FAILED(hr) || packet == nullptr) {
            continue;
        }
        if (packet->dwID == SIMCONNECT_RECV_ID_COMM_BUS) {
            const auto* comm_bus = reinterpret_cast<const SIMCONNECT_RECV_COMM_BUS*>(packet);
            const DWORD data_size = comm_bus->dwArraySize;
            if (data_size > 0) {
                send_to_client(comm_bus->rgData, static_cast<int>(data_size));
            }
        }
    }
}

bool connect_simconnect() {
    HRESULT hr = SimConnect_Open(&g_simconnect, "Fenix Panel Bridge Host", nullptr, 0, 0, 0);
    if (FAILED(hr) || !g_simconnect) {
        log_message("SimConnect_Open failed — start MSFS first.");
        return false;
    }
    hr = SimConnect_SubscribeToCommBusEvent(g_simconnect, kCommBusEvent, kResponseEventName);
    if (FAILED(hr)) {
        log_message("SubscribeToCommBusEvent failed.");
        SimConnect_Close(g_simconnect);
        g_simconnect = nullptr;
        return false;
    }
    log_message("SimConnect CommBus ready.");
    return true;
}

bool start_tcp_server(int port) {
    WSADATA wsa_data {};
    if (WSAStartup(MAKEWORD(2, 2), &wsa_data) != 0) {
        log_message("WSAStartup failed.");
        return false;
    }

    SOCKET listen_socket = socket(AF_INET, SOCK_STREAM, IPPROTO_TCP);
    if (listen_socket == INVALID_SOCKET) {
        log_message("socket() failed.");
        return false;
    }

    BOOL reuse = TRUE;
    setsockopt(listen_socket, SOL_SOCKET, SO_REUSEADDR, reinterpret_cast<const char*>(&reuse), sizeof(reuse));

    sockaddr_in address {};
    address.sin_family = AF_INET;
    address.sin_addr.s_addr = htonl(INADDR_LOOPBACK);
    address.sin_port = htons(static_cast<u_short>(port));

    if (bind(listen_socket, reinterpret_cast<sockaddr*>(&address), sizeof(address)) == SOCKET_ERROR) {
        log_message("bind() failed.");
        closesocket(listen_socket);
        return false;
    }
    if (listen(listen_socket, 1) == SOCKET_ERROR) {
        log_message("listen() failed.");
        closesocket(listen_socket);
        return false;
    }

    char message[128];
    std::snprintf(message, sizeof(message), "TCP server listening on 127.0.0.1:%d", port);
    log_message(message);

    while (true) {
        fd_set read_set;
        FD_ZERO(&read_set);
        FD_SET(listen_socket, &read_set);
        SOCKET max_socket = listen_socket;
        if (g_client_socket != INVALID_SOCKET) {
            FD_SET(g_client_socket, &read_set);
            if (g_client_socket > max_socket) {
                max_socket = g_client_socket;
            }
        }

        timeval timeout {};
        timeout.tv_sec = 0;
        timeout.tv_usec = 20000;
        const int ready = select(static_cast<int>(max_socket + 1), &read_set, nullptr, nullptr, &timeout);
        if (ready > 0) {
            if (FD_ISSET(listen_socket, &read_set)) {
                close_client_socket();
                g_client_socket = accept(listen_socket, nullptr, nullptr);
                if (g_client_socket != INVALID_SOCKET) {
                    log_message("Python client connected.");
                }
            }
            if (g_client_socket != INVALID_SOCKET && FD_ISSET(g_client_socket, &read_set)) {
                handle_client_data();
            }
        }
        process_simconnect_messages();
    }
}

}  // namespace

int main(int argc, char** argv) {
    int port = kDefaultPort;
    if (argc >= 2) {
        port = std::atoi(argv[1]);
    }
    log_message("Starting Fenix Panel Bridge Host…");
    if (!connect_simconnect()) {
        return 1;
    }
    return start_tcp_server(port) ? 0 : 1;
}
