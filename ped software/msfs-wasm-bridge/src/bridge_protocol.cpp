#include "bridge_protocol.h"

#include <MSFS/MSFS_Events.h>
#include <MSFS/MSFS_Vars.h>

#include <cctype>
#include <cstdio>
#include <cstring>

namespace {

constexpr int kMaxBatchNames = 64;
constexpr int kMaxNameLength = 96;
constexpr int kMaxSubscribedLvars = 32;

FsUnitId g_number_unit = FS_INVALID_UNIT;
char g_subscribed_names[kMaxSubscribedLvars][kMaxNameLength] = {};
double g_subscribed_last[kMaxSubscribedLvars] = {};
bool g_subscribed_valid[kMaxSubscribedLvars] = {};
int g_subscribed_count = 0;

void ensure_units() {
    if (g_number_unit == FS_INVALID_UNIT) {
        g_number_unit = fsVarsGetUnitId("Number");
    }
}

const char* find_key(const char* json, const char* key) {
    char pattern[64];
    std::snprintf(pattern, sizeof(pattern), "\"%s\"", key);
    const char* pos = std::strstr(json, pattern);
    if (!pos) {
        return nullptr;
    }
    pos = std::strchr(pos + std::strlen(pattern), ':');
    return pos ? pos + 1 : nullptr;
}

bool parse_quoted_string(const char* json, char* out, int out_size) {
    if (!json) {
        return false;
    }
    while (*json && std::isspace(static_cast<unsigned char>(*json))) {
        ++json;
    }
    if (*json != '"') {
        return false;
    }
    ++json;
    int index = 0;
    while (*json && *json != '"' && index + 1 < out_size) {
        out[index++] = *json++;
    }
    out[index] = '\0';
    return index > 0;
}

bool parse_double_value(const char* json, double* out) {
    if (!json) {
        return false;
    }
    while (*json && std::isspace(static_cast<unsigned char>(*json))) {
        ++json;
    }
    return std::sscanf(json, "%lf", out) == 1;
}

bool parse_int_value(const char* json, int* out) {
    if (!json) {
        return false;
    }
    while (*json && std::isspace(static_cast<unsigned char>(*json))) {
        ++json;
    }
    return std::sscanf(json, "%d", out) == 1;
}

bool starts_with(const char* value, const char* prefix) {
    return value && prefix && std::strncmp(value, prefix, std::strlen(prefix)) == 0;
}

bool normalize_lvar_name(const char* input, char* out, int out_size) {
    if (!input || !*input) {
        return false;
    }
    if (starts_with(input, "L:")) {
        std::snprintf(out, static_cast<std::size_t>(out_size), "%s", input);
        return true;
    }
    std::snprintf(out, static_cast<std::size_t>(out_size), "L:%s", input);
    return true;
}

bool normalize_hevent_name(const char* input, char* out, int out_size) {
    if (!input || !*input) {
        return false;
    }
    if (starts_with(input, "H:")) {
        std::snprintf(out, static_cast<std::size_t>(out_size), "%s", input);
        return true;
    }
    std::snprintf(out, static_cast<std::size_t>(out_size), "H:%s", input);
    return true;
}

bool read_lvar(const char* name, double* value) {
    ensure_units();
    FsLVarId id = fsVarsGetLVarId(name);
    if (id == FS_VAR_INVALID_ID) {
        return false;
    }
    FsVarError err = fsVarsLVarGet(id, g_number_unit, value);
    return err == FS_VAR_ERROR_NONE;
}

bool write_lvar(const char* name, double value) {
    ensure_units();
    FsLVarId id = fsVarsGetLVarId(name);
    if (id == FS_VAR_INVALID_ID) {
        id = fsVarsRegisterLVar(name);
    }
    if (id == FS_VAR_INVALID_ID) {
        return false;
    }
    FsVarError err = fsVarsLVarSet(id, g_number_unit, value);
    return err == FS_VAR_ERROR_NONE;
}

bool send_hevent(const char* name) {
    FsHEventId id = fsEventsRegisterHEvent(name);
    if (id == FS_EVENT_INVALID_ID) {
        return false;
    }
    FsVarParamArray params {};  // size=0, array=nullptr by default
    return fsEventsHEventCall(id, params) == FS_EVENTS_ERROR_NONE;
}

bool read_avar(const char* name, const char* unit_name, int index, double* value) {
    FsAVarId id = fsVarsGetAVarId(name);
    if (id == FS_VAR_INVALID_ID) {
        return false;
    }
    FsUnitId unit = fsVarsGetUnitId(unit_name && *unit_name ? unit_name : "Number");
    FsVarParamVariant variant {};
    variant.type = FsVarParamTypeInteger;
    variant.intValue = static_cast<unsigned int>(index);
    FsVarParamArray params {};
    params.size = 1;
    params.array = &variant;
    FsVarError err = fsVarsAVarGet(id, unit, params, value, FS_OBJECT_ID_USER_AIRCRAFT);
    return err == FS_VAR_ERROR_NONE;
}

int collect_batch_names(const char* names_json, char names[][kMaxNameLength], int max_names) {
    if (!names_json) {
        return 0;
    }
    while (*names_json && std::isspace(static_cast<unsigned char>(*names_json))) {
        ++names_json;
    }
    if (*names_json != '[') {
        return 0;
    }
    ++names_json;

    int count = 0;
    while (*names_json && count < max_names) {
        while (*names_json && (*names_json == ',' || std::isspace(static_cast<unsigned char>(*names_json)))) {
            ++names_json;
        }
        if (*names_json == ']') {
            break;
        }
        if (*names_json != '"') {
            break;
        }
        ++names_json;
        int index = 0;
        while (*names_json && *names_json != '"' && index + 1 < kMaxNameLength) {
            names[count][index++] = *names_json++;
        }
        names[count][index] = '\0';
        if (*names_json == '"') {
            ++names_json;
        }
        char normalized[kMaxNameLength];
        if (normalize_lvar_name(names[count], normalized, kMaxNameLength)) {
            std::snprintf(names[count], kMaxNameLength, "%s", normalized);
            ++count;
        }
    }
    return count;
}

int collect_subscribe_names(const char* names_json, char names[][kMaxNameLength], int max_names) {
    return collect_batch_names(names_json, names, max_names);
}

void reset_subscriptions() {
    g_subscribed_count = 0;
    for (int i = 0; i < kMaxSubscribedLvars; ++i) {
        g_subscribed_names[i][0] = '\0';
        g_subscribed_last[i] = 0.0;
        g_subscribed_valid[i] = false;
    }
}

}  // namespace

namespace fcp {

void tick_lvar_push(char* push_buffer, std::size_t push_capacity, bool* has_push) {
    if (!push_buffer || !has_push || push_capacity < 32) {
        return;
    }
    *has_push = false;
    if (g_subscribed_count <= 0) {
        return;
    }

    std::size_t offset = 0;
    offset += std::snprintf(
        push_buffer + offset,
        push_capacity - offset,
        "{\"op\":\"lvar_push\",\"values\":[");
    bool first = true;
    for (int i = 0; i < g_subscribed_count; ++i) {
        double value = 0.0;
        if (!read_lvar(g_subscribed_names[i], &value)) {
            continue;
        }
        if (g_subscribed_valid[i] && value == g_subscribed_last[i]) {
            continue;
        }
        g_subscribed_last[i] = value;
        g_subscribed_valid[i] = true;
        if (!first) {
            offset += std::snprintf(push_buffer + offset, push_capacity - offset, ",");
        }
        first = false;
        offset += std::snprintf(
            push_buffer + offset,
            push_capacity - offset,
            "[\"%s\",%.6f]",
            g_subscribed_names[i],
            value);
        *has_push = true;
        if (offset >= push_capacity - 16) {
            break;
        }
    }
    if (!*has_push) {
        push_buffer[0] = '\0';
        return;
    }
    std::snprintf(push_buffer + offset, push_capacity - offset, "]}");
}

bool handle_bridge_request(const char* request, std::size_t request_size, char* response, std::size_t response_capacity) {
    if (!request || request_size == 0 || !response || response_capacity < 32) {
        return false;
    }

    char op[32] = {};
    if (!parse_quoted_string(find_key(request, "op"), op, sizeof(op))) {
        std::snprintf(response, response_capacity, "{\"ok\":0,\"error\":\"missing_op\"}");
        return true;
    }

    if (std::strcmp(op, "ping") == 0) {
        std::snprintf(response, response_capacity, "{\"op\":\"ping_rsp\",\"ok\":1}");
        return true;
    }

    if (std::strcmp(op, "get_lvar") == 0) {
        char name[kMaxNameLength] = {};
        char normalized[kMaxNameLength] = {};
        parse_quoted_string(find_key(request, "name"), name, sizeof(name));
        normalize_lvar_name(name, normalized, sizeof(normalized));
        double value = 0.0;
        const bool ok = read_lvar(normalized, &value);
        std::snprintf(
            response,
            response_capacity,
            "{\"op\":\"get_lvar_rsp\",\"ok\":%d,\"name\":\"%s\",\"value\":%.6f}",
            ok ? 1 : 0,
            normalized,
            value);
        return true;
    }

    if (std::strcmp(op, "set_lvar") == 0) {
        char name[kMaxNameLength] = {};
        char normalized[kMaxNameLength] = {};
        double value = 0.0;
        parse_quoted_string(find_key(request, "name"), name, sizeof(name));
        parse_double_value(find_key(request, "value"), &value);
        normalize_lvar_name(name, normalized, sizeof(normalized));
        const bool ok = write_lvar(normalized, value);
        std::snprintf(response, response_capacity, "{\"op\":\"set_lvar_rsp\",\"ok\":%d}", ok ? 1 : 0);
        return true;
    }

    if (std::strcmp(op, "send_hevent") == 0) {
        char name[kMaxNameLength] = {};
        char normalized[kMaxNameLength] = {};
        parse_quoted_string(find_key(request, "name"), name, sizeof(name));
        normalize_hevent_name(name, normalized, sizeof(normalized));
        const bool ok = send_hevent(normalized);
        std::snprintf(response, response_capacity, "{\"op\":\"send_hevent_rsp\",\"ok\":%d}", ok ? 1 : 0);
        return true;
    }

    if (std::strcmp(op, "get_avar") == 0) {
        char name[kMaxNameLength] = {};
        char unit[32] = {"Number"};
        int index = 0;
        double value = 0.0;
        parse_quoted_string(find_key(request, "name"), name, sizeof(name));
        parse_quoted_string(find_key(request, "unit"), unit, sizeof(unit));
        parse_int_value(find_key(request, "index"), &index);
        const bool ok = read_avar(name, unit, index, &value);
        std::snprintf(
            response,
            response_capacity,
            "{\"op\":\"get_avar_rsp\",\"ok\":%d,\"value\":%.6f}",
            ok ? 1 : 0,
            value);
        return true;
    }

    if (std::strcmp(op, "batch_get") == 0) {
        char names[kMaxBatchNames][kMaxNameLength] = {};
        const int count = collect_batch_names(find_key(request, "names"), names, kMaxBatchNames);
        std::size_t offset = 0;
        offset += std::snprintf(response + offset, response_capacity - offset, "{\"op\":\"batch_get_rsp\",\"ok\":1,\"values\":[");
        for (int i = 0; i < count; ++i) {
            double value = 0.0;
            const bool ok = read_lvar(names[i], &value);
            if (i > 0) {
                offset += std::snprintf(response + offset, response_capacity - offset, ",");
            }
            offset += std::snprintf(
                response + offset,
                response_capacity - offset,
                "[\"%s\",%.6f,%d]",
                names[i],
                value,
                ok ? 1 : 0);
            if (offset >= response_capacity - 16) {
                break;
            }
        }
        std::snprintf(response + offset, response_capacity - offset, "]}");
        return true;
    }

    if (std::strcmp(op, "subscribe_lvars") == 0) {
        char names[kMaxSubscribedLvars][kMaxNameLength] = {};
        const int count = collect_subscribe_names(find_key(request, "names"), names, kMaxSubscribedLvars);
        reset_subscriptions();
        for (int i = 0; i < count && g_subscribed_count < kMaxSubscribedLvars; ++i) {
            std::snprintf(
                g_subscribed_names[g_subscribed_count],
                kMaxNameLength,
                "%s",
                names[i]);
            g_subscribed_last[g_subscribed_count] = 0.0;
            g_subscribed_valid[g_subscribed_count] = false;
            ++g_subscribed_count;
        }
        std::snprintf(
            response,
            response_capacity,
            "{\"op\":\"subscribe_lvars_rsp\",\"ok\":1,\"count\":%d}",
            g_subscribed_count);
        return true;
    }

    std::snprintf(response, response_capacity, "{\"ok\":0,\"error\":\"unknown_op\"}");
    return true;
}

}  // namespace fcp
