#include "../librevna_minimal_driver.hpp"

#include <algorithm>
#include <array>
#include <chrono>
#include <cmath>
#include <complex>
#include <cstdint>
#include <exception>
#include <random>
#include <string>
#include <string_view>
#include <stdexcept>
#include <thread>
#include <utility>
#include <vector>

#include "librevna_protocol_common.hpp"

namespace radar::drivers {
namespace detail = radar::drivers::librevna::detail;
namespace {

constexpr std::uint32_t kNativeAcquireMaxAttempts = 3U;

// Derive the budget the whole multi-point sweep is allowed to take before the
// first datapoint must arrive (#7): a fixed setup cost plus the expected dwell
// (points / IFBW) with a generous margin, clamped to the overall hard cap. The
// per-gap stall timeout then governs progress once datapoints start flowing.
[[nodiscard]] auto native_initial_sweep_budget(const config::RadarSweepSettings& sweep)
    -> std::chrono::milliseconds {
    const float points = std::max(1.0F, static_cast<float>(sweep.points));
    const float if_bw = std::max(1.0F, sweep.if_bandwidth_hz);
    const double dwell_ms =
        (static_cast<double>(points) / static_cast<double>(if_bw)) * 1000.0 *
        static_cast<double>(detail::kNativeSweepDwellMargin);
    const double total_ms = static_cast<double>(detail::kNativeSweepSetupBudgetMs) + dwell_ms;
    const auto budget = std::chrono::milliseconds(static_cast<std::int64_t>(total_ms));
    return std::clamp<std::chrono::milliseconds>(
        budget,
        std::chrono::milliseconds(detail::kNativeSweepPerGapTimeoutMs),
        std::chrono::milliseconds(detail::kNativeSweepHardCapMs)
    );
}

// One synthetic GPR reflector. `range_m` is its physical depth, `reflection`
// is the dimensionless complex reflection coefficient (|Γ| ≤ 1).
struct MockTarget {
    float range_m;
    float reflection_magnitude;
};

// Three reflectors at GPR-typical depths: a strong near-surface scatterer,
// a mid-depth target, and a weak deeper one. The magnitudes are tuned so the
// summed S21 stays within unit modulus across the sweep band.
constexpr std::array<MockTarget, 3> kMockTargets = {{
    {0.45F, 0.55F},
    {1.30F, 0.30F},
    {2.90F, 0.18F},
}};

// Group velocity in moderately wet soil (≈ c / sqrt(εr), εr ≈ 4). The choice
// is what maps reflector depth to round-trip phase delay; it is held constant
// to keep the simulator deterministic.
constexpr float kGroundVelocityMps = 1.5e8F;

// Soil attenuation grows with frequency. Calibrated so a target at 3 m sees
// roughly −20 dB extra loss at 6 GHz on top of geometric spreading.
constexpr float kAttenuationCoeffPerMeterAtRefHz = 0.22F;
constexpr float kAttenuationReferenceHz = 6e9F;

// Antenna mismatch dominates S11: simulate one shallow reflection right at
// the connector, plus a small amount of cross-coupling from S21 targets.
constexpr float kS11ConnectorReflection = 0.55F;
constexpr float kS11ConnectorRangeM = 0.02F;
constexpr float kS11CrossCouplingFactor = 0.06F;

// Noise floor in linear voltage units. Real LibreVNA hits ~ −90 dB at 1 kHz
// IFBW; pick something a touch noisier so the GPR processor has to work.
constexpr float kNoiseAmplitudeLinear = 0.004F;

// Minimum simulated dwell so 0-point or pathological configs don't busy-loop.
constexpr auto kMockMinimumSweepDuration = std::chrono::microseconds(50);

// Compute the dwell time the mock pretends to spend on the device. Mirrors
// the real LibreVNA contract: per-point dwell ≈ 1 / IFBW. Capped so absurd
// configs (IFBW ≈ 0 or huge sweeps) cannot freeze the producer for hours.
[[nodiscard]] auto mock_target_sweep_duration(const config::RadarSweepSettings& sweep)
    -> std::chrono::nanoseconds {
    const float points = std::max(1.0F, static_cast<float>(sweep.points));
    const float if_bw = std::max(1.0F, sweep.if_bandwidth_hz);
    const double seconds = static_cast<double>(points) / static_cast<double>(if_bw);
    const auto duration_ns = std::chrono::nanoseconds(
        static_cast<std::chrono::nanoseconds::rep>(seconds * 1e9)
    );
    constexpr auto kHardCap = std::chrono::seconds(5);
    return std::clamp<std::chrono::nanoseconds>(duration_ns, kMockMinimumSweepDuration, kHardCap);
}

[[nodiscard]] auto is_retryable_native_acquire_error(std::string_view message) -> bool {
    // A stop request must not be retried: drain to the caller immediately (#26).
    if (message.find("aborted by stop request") != std::string_view::npos) {
        return false;
    }

    constexpr std::array<std::string_view, 8> kRetryableSubstrings = {
        "Timeout waiting for expected LibreVNA packet type",
        "Timeout waiting for LibreVNA ACK",
        "LibreVNA returned NACK",
        "Failed to read LibreVNA USB bulk packet",
        "Failed to write LibreVNA USB bulk packet",
        // #31: a transient USB error often triggers a brief device re-enumeration,
        // so the device may be momentarily absent or its handle invalidated when
        // we reconnect. Treat these as retryable; the reconnect path absorbs the
        // re-enumeration with a short bounded discovery backoff.
        "No compatible LibreVNA USB device found",
        "LibreVNA native handle is not open",
        "LibreVNA USB handle is not open",
    };

    return std::any_of(
        kRetryableSubstrings.begin(),
        kRetryableSubstrings.end(),
        [message](std::string_view needle) {
            return message.find(needle) != std::string_view::npos;
        }
    );
}

}  // namespace

LibreVnaMinimalDriver::LibreVnaMinimalDriver(LibreVnaMinimalDriverSettings settings) : settings_(std::move(settings)) {}

void LibreVnaMinimalDriver::open() {
    if (is_open_) {
        return;
    }
    if (settings_.sweep.points == 0U) {
        throw std::runtime_error("Radar sweep points must be > 0");
    }

    if (settings_.mode == config::DriverMode::Native) {
        open_native();
    }

    is_open_ = true;
}

void LibreVnaMinimalDriver::close() {
    if (!is_open_) {
        return;
    }

    if (settings_.mode == config::DriverMode::Native) {
        close_native();
    }

    is_open_ = false;
}

void LibreVnaMinimalDriver::set_active_combo(const ipc::ComboKey& combo) {
    active_combo_ = combo;
}

auto LibreVnaMinimalDriver::acquire_sweep() -> SweepTrace {
    if (!is_open_) {
        throw std::runtime_error("Radar driver is not open");
    }

    ++sweep_index_;
    switch (settings_.mode) {
        case config::DriverMode::Mock:
            return acquire_mock();
        case config::DriverMode::Native: {
            std::exception_ptr last_exception{};
            std::string last_message{};

            for (std::uint32_t attempt = 1; attempt <= kNativeAcquireMaxAttempts; ++attempt) {
                try {
                    return acquire_native();
                } catch (const std::exception& exception) {
                    last_exception = std::current_exception();
                    last_message = exception.what();

                    if (!is_retryable_native_acquire_error(last_message) || attempt == kNativeAcquireMaxAttempts) {
                        break;
                    }
                    if (detail::native_stop_requested()) {
                        break;  // #26: do not waste reconnect attempts while shutting down.
                    }

                    // #31: recover from transient USB/protocol stalls without
                    // destroying the libusb_context. Release only the interface
                    // and handle, then reopen against the surviving context so
                    // we ride out a brief device re-enumeration instead of
                    // re-initialising libusb from scratch on every retry.
                    rx_buffer_.clear();
                    packet_queue_.clear();
                    if (usb_handle_ != nullptr && interface_claimed_) {
                        libusb_release_interface(usb_handle_, detail::kUsbInterface);
                        interface_claimed_ = false;
                    }
                    if (usb_handle_ != nullptr) {
                        libusb_close(usb_handle_);
                        usb_handle_ = nullptr;
                    }
                    protocol_version_ = 0;
                    device_num_ports_ = 0;
                    open_native();  // Reuses the surviving usb_context_ and retries discovery.
                }
            }

            if (last_exception != nullptr) {
                std::rethrow_exception(last_exception);
            }
            throw std::runtime_error("Native acquisition failed without exception detail");
        }
        default:
            throw std::runtime_error("Unsupported radar driver mode");
    }
}

auto LibreVnaMinimalDriver::acquire_mock() -> SweepTrace {
    // Synthesise a frequency-domain VNA response containing several discrete
    // reflectors at known depths, plus light Gaussian noise. The sweep dwells
    // for a realistic duration derived from the configured IF bandwidth so
    // downstream stages cannot be flooded faster than a real device would
    // produce data.
    const auto started_at = std::chrono::steady_clock::now();
    const auto target_duration = mock_target_sweep_duration(settings_.sweep);

    SweepTrace trace{};
    trace.frequency_hz.reserve(settings_.sweep.points);
    trace.s11.reserve(settings_.sweep.points);
    trace.s21.reserve(settings_.sweep.points);

    const float span_hz = settings_.sweep.stop_hz - settings_.sweep.start_hz;
    const float denominator =
        settings_.sweep.points > 1U ? static_cast<float>(settings_.sweep.points - 1U) : 1.0F;

    // A tiny per-sweep range drift gives the rendered B-scan a visible motion
    // signature so the simulator does not look frozen.
    const float range_drift_m =
        0.01F * std::sin(0.07F * static_cast<float>(sweep_index_));

    // Combo-dependent variation. Without this the mock returns near-identical
    // S21 for every (input, output) combo and an eight-combo pass-through plot
    // collapses into a single visible trace. The factors below are arbitrary
    // but chosen small enough that the overall response stays in a reasonable
    // band and large enough that each pair is visually distinct.
    const auto input_pos = static_cast<float>(active_combo_.input_pos);
    const auto output_pos = static_cast<float>(active_combo_.output_pos);
    const float combo_amplitude_gain = 0.55F + 0.08F * input_pos + 0.05F * output_pos;
    const float combo_phase_offset = 0.4F * input_pos + 0.9F * output_pos;
    const float combo_range_offset_m = 0.05F * input_pos + 0.12F * output_pos;

    // Deterministic-per-sweep noise so two consecutive frames look distinct
    // but the test stays reproducible for any given sweep index.
    std::mt19937 noise_engine(
        static_cast<std::uint32_t>(0x9E3779B9ULL ^ sweep_index_)
    );
    std::normal_distribution<float> noise_dist(0.0F, kNoiseAmplitudeLinear);

    for (std::uint32_t point = 0; point < settings_.sweep.points; ++point) {
        const float ratio = static_cast<float>(point) / denominator;
        const float frequency_hz = settings_.sweep.start_hz + span_hz * ratio;
        const float frequency_scale = frequency_hz / kAttenuationReferenceHz;

        std::complex<float> s21_total{0.0F, 0.0F};
        std::complex<float> s11_total{0.0F, 0.0F};

        for (const auto& target : kMockTargets) {
            const float range_m = target.range_m + range_drift_m + combo_range_offset_m;
            // Round-trip phase: 2π·f·(2R/v).
            const float round_trip_phase =
                2.0F * detail::kPi * frequency_hz * (2.0F * range_m / kGroundVelocityMps);
            // Geometric spreading: 1/(1 + R) keeps near-zero ranges finite.
            const float spreading = 1.0F / (1.0F + range_m);
            // Frequency-dependent soil attenuation in linear amplitude.
            const float attenuation =
                std::exp(-kAttenuationCoeffPerMeterAtRefHz * range_m * frequency_scale);

            const std::complex<float> contribution = std::polar<float>(
                target.reflection_magnitude * spreading * attenuation * combo_amplitude_gain,
                -round_trip_phase + combo_phase_offset
            );
            s21_total += contribution;
            s11_total += kS11CrossCouplingFactor * contribution;
        }

        // Antenna mismatch dominates the near-field S11 response.
        const float antenna_phase =
            2.0F * detail::kPi * frequency_hz * (2.0F * kS11ConnectorRangeM / kGroundVelocityMps);
        s11_total += std::polar<float>(kS11ConnectorReflection, -antenna_phase);

        // Independent noise per channel; complex variance ≈ kNoiseAmplitudeLinear².
        s21_total += std::complex<float>(noise_dist(noise_engine), noise_dist(noise_engine));
        s11_total += std::complex<float>(noise_dist(noise_engine), noise_dist(noise_engine));

        trace.frequency_hz.push_back(frequency_hz);
        trace.s11.push_back({.re = s11_total.real(), .im = s11_total.imag()});
        trace.s21.push_back({.re = s21_total.real(), .im = s21_total.imag()});
    }

    // Honour the IFBW-derived dwell time. If generation already took longer
    // than the simulated device would have needed (huge `points` × CPU jitter)
    // we skip the sleep so the producer does not fall further behind.
    const auto elapsed = std::chrono::steady_clock::now() - started_at;
    if (elapsed < target_duration) {
        std::this_thread::sleep_for(target_duration - elapsed);
    }

    return trace;
}

auto LibreVnaMinimalDriver::acquire_native() -> SweepTrace {
    if (usb_handle_ == nullptr) {
        throw std::runtime_error("LibreVNA native handle is not open");
    }

    // Drop stale datapoints left in queue by previous operations.
    while (pop_packet(detail::kPacketVnaDatapoint).has_value()) {
    }

    send_packet_no_payload(detail::kPacketInitiateSweep, true);

    SweepTrace trace{};
    trace.frequency_hz.assign(settings_.sweep.points, 0.0F);
    trace.s11.assign(settings_.sweep.points, ipc::Complex32{});
    trace.s21.assign(settings_.sweep.points, ipc::Complex32{});

    std::vector<std::uint8_t> received(settings_.sweep.points, 0U);
    std::uint32_t received_count = 0;

    // #7: the per-datapoint deadline is rebased every time a fresh point lands
    // (or the first point must arrive within the size-derived budget), so a
    // large sweep is not killed by one fixed ~1.5s timeout. An independent hard
    // cap bounds the whole sweep against a device that streams forever.
    const auto now = std::chrono::steady_clock::now();
    const auto hard_cap_deadline = now + std::chrono::milliseconds(detail::kNativeSweepHardCapMs);
    auto gap_deadline = std::min(now + native_initial_sweep_budget(settings_.sweep), hard_cap_deadline);

    while (received_count < settings_.sweep.points) {
        // #26: honour a stop request observed during the (chunked) USB wait so
        // SIGTERM aborts the sweep promptly instead of after the full budget.
        if (detail::native_stop_requested()) {
            throw std::runtime_error("Native sweep aborted by stop request");
        }
        if (std::chrono::steady_clock::now() >= hard_cap_deadline) {
            throw std::runtime_error(
                "Native sweep exceeded hard cap (" + std::to_string(received_count) + "/" +
                std::to_string(settings_.sweep.points) + " points received)"
            );
        }

        const auto wait_deadline = std::min(gap_deadline, hard_cap_deadline);

        NativePacket packet{};
        try {
            packet = wait_for_packet(detail::kPacketVnaDatapoint, wait_deadline);
        } catch (const std::exception& exception) {
            throw std::runtime_error(
                "Timeout while collecting VNADatapoints (" + std::to_string(received_count) + "/" +
                std::to_string(settings_.sweep.points) + " points received): " + exception.what()
            );
        }

        DecodedVnaDatapoint datapoint{};
        if (!decode_vna_datapoint_traces(packet.payload, datapoint)) {
            throw std::runtime_error("Failed to decode traces from VNADatapoint packet");
        }
        if (datapoint.point_number >= settings_.sweep.points) {
            throw std::runtime_error("Received out-of-range VNADatapoint index");
        }

        if (received[datapoint.point_number] == 0U) {
            received[datapoint.point_number] = 1U;
            ++received_count;
        }

        trace.frequency_hz[datapoint.point_number] = datapoint.frequency_hz;
        trace.s11[datapoint.point_number] = datapoint.s11;
        trace.s21[datapoint.point_number] = datapoint.s21;

        // Extend the per-gap stall timeout now that progress was made.
        gap_deadline = std::chrono::steady_clock::now() +
                       std::chrono::milliseconds(detail::kNativeSweepPerGapTimeoutMs);
    }

    return trace;
}

void LibreVnaMinimalDriver::validate_device_info_payload(std::span<const std::uint8_t> payload) const {
    if (payload.size() != detail::kDeviceInfoPayloadSize) {
        throw std::runtime_error("Unexpected DeviceInfo payload size");
    }

    const auto protocol = detail::read_u16_le(payload, detail::kDeviceInfoProtocolOffset);
    if (protocol != detail::kProtocolV14) {
        throw std::runtime_error("Unsupported LibreVNA protocol version (expected v14)");
    }

    const auto ports = payload[detail::kDeviceInfoNumPortsOffset];
    if (ports < 2U) {
        throw std::runtime_error("LibreVNA reported invalid number of ports");
    }
}

}  // namespace radar::drivers
