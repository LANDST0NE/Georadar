#pragma once

#include <cstdint>
#include <string>

namespace radar::locator {

// Static configuration for the locator TCP server, mirrored from `run.locator_server`
// in `run_config.json`. Values are validated by the config parser before reaching here.
struct LocatorServerConfig {
    bool enabled = true;
    std::string host = "0.0.0.0";
    std::uint16_t port = 8888;
    std::uint32_t device_id = 3;
    std::uint32_t protocol_version = 1;
    std::uint32_t max_payload_bytes = 64U * 1024U;
    std::uint32_t client_queue_size = 32;
};

}  // namespace radar::locator
