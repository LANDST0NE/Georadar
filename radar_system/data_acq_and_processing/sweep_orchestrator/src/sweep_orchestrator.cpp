#include "sweep_orchestrator.hpp"

#include <algorithm>
#include <chrono>
#include <cstdint>
#include <exception>
#include <iostream>
#include <stdexcept>
#include <thread>
#include <vector>

namespace radar::acq {
namespace {

// Wait-for-device retry tuning (mirror of python matrix_raw_producer._open_radar_with_retry):
// a device that is absent at boot or disappears mid-run must never kill the orchestrator,
// only make it wait. Backoff is capped so a long absence does not busy-spin, and every wait
// is interruptible by stop_requested for a prompt clean exit.
constexpr std::uint32_t kOpenRetryMinMs = 1'000U;
constexpr std::uint32_t kOpenRetryMaxMs = 10'000U;
// Throttle open-failure logging during a long wait so a permanently absent device does not
// flood the process log: log the first failure, then every Nth attempt.
constexpr std::uint64_t kOpenRetryLogEvery = 30U;

[[nodiscard]] inline auto should_stop(const std::atomic<bool>& stop_requested) -> bool {
    return stop_requested.load(std::memory_order_relaxed);
}

void sleep_if_needed_ms(std::uint32_t delay_ms) {
    if (delay_ms == 0U) {
        return;
    }
    std::this_thread::sleep_for(std::chrono::milliseconds(delay_ms));
}

// Interruptible sleep: returns true if a stop was requested while waiting.
[[nodiscard]] auto interruptible_sleep_ms(std::uint32_t delay_ms, const std::atomic<bool>& stop_requested) -> bool {
    constexpr std::uint32_t kPollMs = 50U;
    std::uint32_t waited = 0U;
    while (waited < delay_ms) {
        if (should_stop(stop_requested)) {
            return true;
        }
        const std::uint32_t chunk = std::min(kPollMs, delay_ms - waited);
        std::this_thread::sleep_for(std::chrono::milliseconds(chunk));
        waited += chunk;
    }
    return should_stop(stop_requested);
}

void validate_sweep(const drivers::SweepTrace& sweep) {
    if (sweep.frequency_hz.size() != sweep.s11.size() || sweep.frequency_hz.size() != sweep.s21.size()) {
        throw std::runtime_error("Radar driver returned inconsistent sweep vectors");
    }
}

class DriverLifecycleGuard {
  public:
    DriverLifecycleGuard(
        drivers::RadarDriver& radar_driver,
        drivers::SwitchDriver& input_switch_driver,
        drivers::SwitchDriver& output_switch_driver
    )
        : radar_driver_(radar_driver),
          input_switch_driver_(input_switch_driver),
          output_switch_driver_(output_switch_driver) {}

    ~DriverLifecycleGuard() noexcept {
        if (!active_) {
            return;
        }

        // Shutdown should never hide the primary error path.
        try {
            output_switch_driver_.close();
        } catch (...) {
        }
        try {
            input_switch_driver_.close();
        } catch (...) {
        }
        try {
            radar_driver_.close();
        } catch (...) {
        }
    }

    void open_all() {
        radar_driver_.open();
        input_switch_driver_.open();
        output_switch_driver_.open();
        active_ = true;
    }

    // Open all devices, retrying forever with capped exponential backoff until success or
    // stop. Used for both the initial open and every in-loop reopen, so a device that is
    // absent at boot or disappears mid-run never kills the orchestrator — it just waits.
    // Returns false only if a stop was requested before any device became available.
    [[nodiscard]] auto open_all_with_retry(const std::atomic<bool>& stop_requested) -> bool {
        // Drop any partial state from a previous open before retrying.
        close_all();

        std::uint64_t attempt = 0;
        std::uint32_t delay_ms = kOpenRetryMinMs;
        while (!should_stop(stop_requested)) {
            try {
                open_all();
                if (attempt > 0) {
                    std::cerr << "sweep_orchestrator: devices opened after " << (attempt + 1) << " attempt(s)\n";
                }
                return true;
            } catch (const std::exception& exc) {
                // Best-effort: drop any partial open before the next attempt.
                close_all();
                ++attempt;
                if (attempt == 1 || attempt % kOpenRetryLogEvery == 0) {
                    std::cerr << "sweep_orchestrator: devices not available (attempt " << attempt
                              << "); retrying up to every " << (kOpenRetryMaxMs / 1'000U)
                              << "s until present: " << exc.what() << '\n';
                }
                if (interruptible_sleep_ms(delay_ms, stop_requested)) {
                    return false;
                }
                delay_ms = std::min(delay_ms * 2U, kOpenRetryMaxMs);
            }
        }
        return false;
    }

    void close_all() {
        if (!active_) {
            return;
        }
        output_switch_driver_.close();
        input_switch_driver_.close();
        radar_driver_.close();
        active_ = false;
    }

  private:
    drivers::RadarDriver& radar_driver_;
    drivers::SwitchDriver& input_switch_driver_;
    drivers::SwitchDriver& output_switch_driver_;
    bool active_ = false;
};

// Worst-case serialized size of a collection given the configured combo count and sweep
// point count, using the trace wire format (see ipc::write_trace_collection/write_trace_block):
//   collection header: magic(4) + collection_id(8) + monotonic_ns(8) + trace_count(4)
//                     + capture_start_ns(8) + capture_end_ns(8) = 40 bytes
//   per trace block:   input_pos(4) + output_pos(4) + point_count(4) = 12 bytes
//                     + per point: frequency(4) + s11(8) + s21(8) = 20 bytes
[[nodiscard]] auto worst_case_serialized_bytes(std::size_t combo_count, std::uint32_t sweep_points) -> std::size_t {
    constexpr std::size_t kCollectionHeaderBytes = 40U;
    constexpr std::size_t kTraceHeaderBytes = 12U;
    constexpr std::size_t kBytesPerPoint = 20U;
    const std::size_t per_trace = kTraceHeaderBytes + (static_cast<std::size_t>(sweep_points) * kBytesPerPoint);
    return kCollectionHeaderBytes + (combo_count * per_trace);
}

// Publish a collection on the primary raw ring; tap pushes are strictly best-effort.
// Never throws: an oversize payload is logged-and-dropped (the slot-size budget is also
// validated up front at startup, so this guards only against unexpected runtime growth).
// Returns true if the primary push succeeded.
[[nodiscard]] auto publish_collection(
    ipc::ShmRing& raw_ring,
    ipc::ShmRing* raw_tap_ring,
    const ipc::RawSweepCollection& collection,
    std::uint64_t& oversize_drop_count
) -> bool {
    const auto serialized_collection = ipc::serialize_raw_collection(collection);
    if (!raw_ring.push(serialized_collection)) {
        // Log-and-drop an oversize payload rather than aborting the long-running loop.
        // Throttle so a persistently oversize payload cannot flood the log.
        if (oversize_drop_count % 100 == 0) {
            std::cerr << "sweep_orchestrator: dropped oversize raw payload (" << serialized_collection.size()
                      << " bytes > slot " << raw_ring.slot_size_bytes() << "; drop count="
                      << (oversize_drop_count + 1) << ")\n";
        }
        ++oversize_drop_count;
        return false;
    }
    // Tap ring is for GUI/debug observers only: a tap failure must never abort the primary path.
    if (raw_tap_ring != nullptr) {
        (void)raw_tap_ring->push(serialized_collection);
    }
    return true;
}

}  // namespace

SweepOrchestrator::SweepOrchestrator(
    const config::RunConfig& config,
    drivers::RadarDriver& radar_driver,
    drivers::SwitchDriver& input_switch_driver,
    drivers::SwitchDriver& output_switch_driver,
    ipc::ShmRing& raw_ring,
    ipc::ShmRing* raw_tap_ring
)
    : config_(config),
      radar_driver_(radar_driver),
      input_switch_driver_(input_switch_driver),
      output_switch_driver_(output_switch_driver),
      raw_ring_(raw_ring),
      raw_tap_ring_(raw_tap_ring) {}

void SweepOrchestrator::run(const std::atomic<bool>& stop_requested) {
    // Fail fast on a config error: a slot that is too small for the worst-case payload can
    // never carry a full collection, so report it clearly at startup instead of dropping
    // every collection at runtime.
    const auto worst_case_bytes = worst_case_serialized_bytes(config_.run_combos.size(), config_.radar.sweep.points);
    if (worst_case_bytes > raw_ring_.slot_size_bytes()) {
        throw std::runtime_error(
            "Raw ring slot_size_bytes (" + std::to_string(raw_ring_.slot_size_bytes())
            + ") is too small for the worst-case serialized collection (" + std::to_string(worst_case_bytes)
            + " bytes for " + std::to_string(config_.run_combos.size()) + " combos x "
            + std::to_string(config_.radar.sweep.points) + " points)"
        );
    }

    DriverLifecycleGuard lifecycle_guard(radar_driver_, input_switch_driver_, output_switch_driver_);
    // Wait for the devices to become available before starting: an absent device
    // makes the orchestrator wait, not exit.
    if (!lifecycle_guard.open_all_with_retry(stop_requested)) {
        return;  // stop requested before any device became available
    }

    std::uint64_t collection_id = 0;
    std::uint64_t oversize_drop_count = 0;
    while (!should_stop(stop_requested)) {
        try {
            auto raw_collection = acquire_one_collection(++collection_id, stop_requested);
            if (raw_collection.traces.empty()) {
                if (!config_.runtime.continuous) {
                    break;
                }
                sleep_if_needed_ms(config_.runtime.idle_sleep_ms);
                continue;
            }

            (void)publish_collection(raw_ring_, raw_tap_ring_, raw_collection, oversize_drop_count);

            if (!config_.runtime.continuous) {
                break;
            }
        } catch (const std::exception& exc) {
            // Treat any in-loop device error (timeout/NACK/transient USB or socket glitch/
            // device-not-found-after-glitch) as recoverable: close, wait for the device to
            // come back, and continue. This mirrors the python producer's reconnect-forever
            // policy so a long-running headless appliance survives transient hardware hiccups
            // instead of exiting. Genuinely fatal config errors are caught at startup above
            // (and in main()), reserving non-zero exit for those.
            std::cerr << "sweep_orchestrator: acquisition failed; reopening and waiting for the device: "
                      << exc.what() << '\n';
            if (!config_.runtime.continuous) {
                throw;  // single-run mode has no recovery path; surface the failure
            }
            if (!lifecycle_guard.open_all_with_retry(stop_requested)) {
                break;  // stop requested while waiting to reopen
            }
        }
    }

    lifecycle_guard.close_all();
}

auto SweepOrchestrator::acquire_one_collection(
    std::uint64_t collection_id,
    const std::atomic<bool>& stop_requested
) -> ipc::RawSweepCollection {
    ipc::RawSweepCollection collection{};
    collection.collection_id = collection_id;
    collection.monotonic_ns = ipc::current_monotonic_ns();
    collection.traces.reserve(config_.run_combos.size());
    collection.capture_start_ns = ipc::current_monotonic_ns();
    bool interrupted = false;

    for (const auto& combo : config_.run_combos) {
        if (should_stop(stop_requested)) {
            interrupted = true;
            break;
        }

        // Hardware flow for each combo:
        // 1) switch output path, 2) switch input path, 3) optional settle.
        output_switch_driver_.switch_to(combo.output_pos);
        input_switch_driver_.switch_to(combo.input_pos);
        sleep_if_needed_ms(config_.runtime.settling_ms);

        // Production drivers ignore this; mock drivers use it to give every
        // (input, output) pair its own synthetic response.
        radar_driver_.set_active_combo(combo);
        auto sweep = radar_driver_.acquire_sweep();
        validate_sweep(sweep);

        ipc::SweepTraceBlock trace{};
        trace.combo = combo;
        trace.frequency_hz = std::move(sweep.frequency_hz);
        trace.s11 = std::move(sweep.s11);
        trace.s21 = std::move(sweep.s21);
        collection.traces.push_back(std::move(trace));
    }

    if (interrupted) {
        // Do not emit partial collections when stop was requested mid-cycle.
        collection.traces.clear();
        collection.capture_start_ns = 0;
        collection.capture_end_ns = 0;
        return collection;
    }

    collection.capture_end_ns = collection.traces.empty() ? 0U : ipc::current_monotonic_ns();

    return collection;
}

}  // namespace radar::acq
