#pragma once

#include <array>
#include <csignal>
#include <signal.h>  // POSIX sigaction/NSIG for the chaining stop observer (#26).
#include <cstddef>
#include <cstdint>
#include <cstring>
#include <span>
#include <stdexcept>
#include <utility>

namespace radar::drivers::librevna::detail {

constexpr float kPi = 3.14159265358979323846F;

// Frame format:
// [0]=header, [1..2]=length_le, [3]=packet_type, [...payload...], [crc32_le]
constexpr std::uint8_t kFrameHeader = 0x5A;
constexpr std::size_t kFrameOverheadBytes = 8;
constexpr std::size_t kMaxFrameLengthBytes = 4096;

constexpr unsigned char kEndpointOut = 0x01;
constexpr unsigned char kEndpointIn = 0x81;
constexpr int kUsbInterface = 0;

constexpr std::uint8_t kPacketDeviceInfo = 5;
constexpr std::uint8_t kPacketAck = 7;
constexpr std::uint8_t kPacketNack = 10;
constexpr std::uint8_t kPacketRequestDeviceInfo = 15;
constexpr std::uint8_t kPacketVnaDatapoint = 27;
constexpr std::uint8_t kPacketInitiateSweep = 32;

constexpr std::size_t kDeviceInfoPayloadSize = 57;
constexpr std::size_t kDeviceInfoProtocolOffset = 0;
constexpr std::size_t kDeviceInfoNumPortsOffset = 54;
constexpr std::uint16_t kProtocolV14 = 14;

constexpr std::uint8_t kReferenceFlagMask = 0x10;
constexpr std::uint8_t kPort1Mask = 0x01;
constexpr std::uint8_t kPort2Mask = 0x02;

constexpr std::array<std::pair<std::uint16_t, std::uint16_t>, 3> kSupportedUsbIds = {
    std::pair<std::uint16_t, std::uint16_t>{0x0483, 0x564E},
    std::pair<std::uint16_t, std::uint16_t>{0x0483, 0x4121},
    std::pair<std::uint16_t, std::uint16_t>{0x1209, 0x4121},
};

constexpr int kUsbWriteTimeoutMs = 500;
constexpr int kAckTimeoutMs = 800;
constexpr int kDeviceInfoTimeoutSeconds = 2;
constexpr std::size_t kUsbReadChunkBytes = 16 * 1024;
constexpr int kUsbReadPollMinTimeoutMs = 1;
constexpr int kUsbReadPollMaxTimeoutMs = 50;

// Native sweep timing budget (#7). The native deadline is no longer a single
// fixed value for the whole sweep: instead it is derived from the sweep size
// (fixed setup cost + per-point dwell ≈ points/IFBW) and is extended every
// time a fresh datapoint arrives via a per-gap stall timeout, while an overall
// hard cap bounds a wedged device.
constexpr int kNativeSweepSetupBudgetMs = 500;
constexpr float kNativeSweepDwellMargin = 3.0F;
constexpr int kNativeSweepPerGapTimeoutMs = 1500;
constexpr int kNativeSweepHardCapMs = 60'000;

// Reconnect backoff (#31). After a transient error the device may re-enumerate;
// retry discovery a few times with a short bounded delay before giving up.
constexpr int kNativeDiscoveryRetryAttempts = 10;
constexpr int kNativeDiscoveryRetryDelayMs = 150;

[[nodiscard]] inline auto read_u16_le(std::span<const std::uint8_t> data, std::size_t offset) -> std::uint16_t {
    if ((offset + sizeof(std::uint16_t)) > data.size()) {
        throw std::runtime_error("Failed to decode uint16 from payload");
    }
    return static_cast<std::uint16_t>(data[offset]) |
           (static_cast<std::uint16_t>(data[offset + 1]) << 8U);
}

[[nodiscard]] inline auto read_u32_le(std::span<const std::uint8_t> data, std::size_t offset) -> std::uint32_t {
    if ((offset + sizeof(std::uint32_t)) > data.size()) {
        throw std::runtime_error("Failed to decode uint32 from payload");
    }
    return static_cast<std::uint32_t>(data[offset]) |
           (static_cast<std::uint32_t>(data[offset + 1]) << 8U) |
           (static_cast<std::uint32_t>(data[offset + 2]) << 16U) |
           (static_cast<std::uint32_t>(data[offset + 3]) << 24U);
}

[[nodiscard]] inline auto read_u64_le(std::span<const std::uint8_t> data, std::size_t offset) -> std::uint64_t {
    if ((offset + sizeof(std::uint64_t)) > data.size()) {
        throw std::runtime_error("Failed to decode uint64 from payload");
    }

    std::uint64_t value = 0;
    for (std::size_t index = 0; index < sizeof(std::uint64_t); ++index) {
        value |= static_cast<std::uint64_t>(data[offset + index]) << (index * 8U);
    }
    return value;
}

[[nodiscard]] inline auto read_f32_le(std::span<const std::uint8_t> data, std::size_t offset) -> float {
    const auto raw = read_u32_le(data, offset);
    float out = 0.0F;
    std::memcpy(&out, &raw, sizeof(float));
    return out;
}

inline void write_u16_le(std::span<std::uint8_t> data, std::size_t offset, std::uint16_t value) {
    if ((offset + sizeof(std::uint16_t)) > data.size()) {
        throw std::runtime_error("Failed to encode uint16 into frame");
    }

    data[offset] = static_cast<std::uint8_t>(value & 0xFFU);
    data[offset + 1] = static_cast<std::uint8_t>((value >> 8U) & 0xFFU);
}

inline void write_u32_le(std::span<std::uint8_t> data, std::size_t offset, std::uint32_t value) {
    if ((offset + sizeof(std::uint32_t)) > data.size()) {
        throw std::runtime_error("Failed to encode uint32 into frame");
    }

    data[offset] = static_cast<std::uint8_t>(value & 0xFFU);
    data[offset + 1] = static_cast<std::uint8_t>((value >> 8U) & 0xFFU);
    data[offset + 2] = static_cast<std::uint8_t>((value >> 16U) & 0xFFU);
    data[offset + 3] = static_cast<std::uint8_t>((value >> 24U) & 0xFFU);
}

// Stop responsiveness (#26). The blocking USB loops keep their per-call
// timeouts short and re-poll this flag so a SIGTERM/SIGINT delivered mid-sweep
// is honoured within a few hundred ms instead of only after the whole sweep
// budget has elapsed.
//
// `main()` installs its own SIGINT/SIGTERM handlers before any driver is
// opened, so we chain to (and preserve) whatever handler is already installed
// rather than clobbering it. All state lives in single inline-static slots so
// every translation unit observes the same flag and chain table.
[[nodiscard]] inline auto native_stop_flag() -> volatile std::sig_atomic_t& {
    static volatile std::sig_atomic_t flag = 0;
    return flag;
}

[[nodiscard]] inline auto native_chained_handlers() -> std::array<struct sigaction, NSIG>& {
    static std::array<struct sigaction, NSIG> handlers{};
    return handlers;
}

inline void native_stop_signal_handler(int signal_number) {
    native_stop_flag() = 1;

    // Chain to the previously installed disposition (e.g. main()'s handler) so
    // process-level stop semantics are unchanged.
    if (signal_number < 0 || signal_number >= NSIG) {
        return;
    }
    const auto& prior = native_chained_handlers()[static_cast<std::size_t>(signal_number)];
    if ((prior.sa_flags & SA_SIGINFO) == 0 && prior.sa_handler != nullptr &&
        prior.sa_handler != SIG_DFL && prior.sa_handler != SIG_IGN &&
        prior.sa_handler != native_stop_signal_handler) {
        prior.sa_handler(signal_number);
    }
}

// Lazily install the chaining stop observer for one signal. Must be called
// after main() has installed its handlers (i.e. from open_native()).
inline void install_native_stop_observer_for(int signal_number) {
    if (signal_number < 0 || signal_number >= NSIG) {
        return;
    }

    struct sigaction current{};
    if (sigaction(signal_number, nullptr, &current) != 0) {
        return;
    }
    if (current.sa_handler == native_stop_signal_handler) {
        return;  // Already installed; do not chain to ourselves.
    }

    native_chained_handlers()[static_cast<std::size_t>(signal_number)] = current;

    struct sigaction action{};
    action.sa_handler = native_stop_signal_handler;
    sigemptyset(&action.sa_mask);
    action.sa_flags = current.sa_flags & ~SA_SIGINFO;  // Keep flags such as SA_RESTART.
    sigaction(signal_number, &action, nullptr);
}

inline void install_native_stop_observer() {
    install_native_stop_observer_for(SIGINT);
    install_native_stop_observer_for(SIGTERM);
}

[[nodiscard]] inline auto native_stop_requested() -> bool {
    return native_stop_flag() != 0;
}

}  // namespace radar::drivers::librevna::detail

