#include "data_processor.hpp"

#include <algorithm>
#include <chrono>
#include <cstdint>
#include <iostream>
#include <optional>
#include <span>
#include <stdexcept>
#include <thread>
#include <utility>

#include "bscan_processor.hpp"
#include "gpr_processor.hpp"
#include "passthrough_processor.hpp"

namespace radar::processing {
namespace {

constexpr const char* kDefaultProcessorMode = "pass_through";
constexpr std::size_t kBscanReplayWindow = 50U;

[[nodiscard]] auto replay_history_limit(const config::RunConfig& config) -> std::size_t {
    const auto preprocessed_capacity = static_cast<std::size_t>(std::max<std::uint32_t>(1U, config.rings.preprocessed.capacity));
    const auto results_capacity = static_cast<std::size_t>(std::max<std::uint32_t>(1U, config.rings.results.capacity));
    return std::min({preprocessed_capacity, results_capacity, kBscanReplayWindow});
}

void publish_result_collection(const ipc::ResultCollection& collection, ipc::ShmRing& results_ring) {
    const auto out_bytes = ipc::serialize_result_collection(collection);
    if (!results_ring.push(out_bytes)) {
        throw std::runtime_error("Results ring slot is too small for serialized collection");
    }
}

}  // namespace

DataProcessor::DataProcessor(
    const config::RunConfig& config,
    ipc::ShmRing& preprocessed_ring,
    ipc::ShmRing& results_ring,
    ProcessorRegistry processors,
    radar::locator::TcpServer* locator_server
)
    : config_(config),
      preprocessed_ring_(preprocessed_ring),
      results_ring_(results_ring),
      processors_(std::move(processors)),
      default_processor_mode_(kDefaultProcessorMode),
      live_config_loader_(config.runtime.processing_live_config_path),
      locator_server_(locator_server) {
    if (processors_.empty()) {
        throw std::runtime_error("DataProcessor requires at least one processor");
    }
    if (const auto found = processors_.find(default_processor_mode_); found == processors_.end()) {
        default_processor_mode_ = processors_.begin()->first;
    }
}

void DataProcessor::run(const std::atomic<bool>& stop_requested) {
    std::vector<std::uint8_t> bytes{};
    std::vector<ipc::PreprocessedCollection> preprocessed_history{};
    const std::size_t history_limit = replay_history_limit(config_);
    std::uint64_t last_replayed_revision = live_config_loader_.revision();
    std::uint64_t last_applied_history_command_seq = 0;
    std::uint64_t error_count = 0;
    std::uint64_t consecutive_errors = 0;
    // track the socket-fed speed used for the last reprocess so a change
    // arriving without a live-config revision bump still triggers a reprocess of
    // the current result (gated below by reprocess_current_result).
    std::optional<double> last_reprocessed_socket_speed = std::nullopt;

    while (!stop_requested.load(std::memory_order_relaxed)) {
        try {
            const auto live_config_raw = live_config_loader_.refresh_if_needed();
            const auto live_config = resolve_effective_live_config(live_config_raw);
            const auto live_revision = live_config_loader_.revision();
            auto& processor = resolve_processor(live_config);

            // The effective config folds in latest_socket_speed(); a change there is
            // a reprocess trigger on its own, even when the live revision is unchanged.
            // Mirror the gating in resolve_effective_live_config(): only consider the
            // socket speed when it is actually applied to the effective config.
            const std::optional<double> current_socket_speed =
                (live_config_raw.ignore_socket_speed || locator_server_ == nullptr)
                    ? std::nullopt
                    : locator_server_->latest_socket_speed();
            const bool socket_speed_dirty = current_socket_speed != last_reprocessed_socket_speed;

            if (live_revision != last_replayed_revision || socket_speed_dirty) {
                if (live_config.history_command_seq > last_applied_history_command_seq) {
                    if (live_config.history_command == HistoryCommand::RemoveLast) {
                        if (!preprocessed_history.empty()) {
                            preprocessed_history.pop_back();
                        }
                    } else if (live_config.history_command == HistoryCommand::ClearAll) {
                        preprocessed_history.clear();
                    }
                    last_applied_history_command_seq = live_config.history_command_seq;
                }

                if (!live_config.reprocess_current_result) {
                    // Socket-fed speed updates should affect only future preprocessed collections,
                    // not replay the current history entry.
                } else if (should_replay_entire_history(live_config)) {
                    for (std::size_t index = 0; index < preprocessed_history.size(); ++index) {
                        const auto replay_result = process_collection(
                            preprocessed_history[index],
                            std::span<const ipc::PreprocessedCollection>(preprocessed_history.data(), index),
                            processor,
                            live_config
                        );
                        publish_result_collection(replay_result, results_ring_);
                        publish_locator(replay_result, live_config);
                    }
                } else if (!preprocessed_history.empty()) {
                    const auto replay_result = process_collection(
                        preprocessed_history.back(),
                        std::span<const ipc::PreprocessedCollection>(preprocessed_history.data(), preprocessed_history.size() - 1U),
                        processor,
                        live_config
                    );
                    publish_result_collection(replay_result, results_ring_);
                    publish_locator(replay_result, live_config);
                }
                last_replayed_revision = live_revision;
                //record the speed we just reprocessed with so an
                // unchanged socket value does not retrigger every iteration.
                last_reprocessed_socket_speed = current_socket_speed;
            }

            if (preprocessed_ring_.pop(bytes)) {
                auto preprocessed = ipc::deserialize_preprocessed_collection(bytes);
                preprocessed_history.push_back(std::move(preprocessed));
                while (preprocessed_history.size() > history_limit) {
                    preprocessed_history.erase(preprocessed_history.begin());
                }

                const auto result_collection = process_collection(
                    preprocessed_history.back(),
                    std::span<const ipc::PreprocessedCollection>(preprocessed_history.data(), preprocessed_history.size() - 1U),
                    processor,
                    live_config
                );
                publish_result_collection(result_collection, results_ring_);
                publish_locator(result_collection, live_config);
                consecutive_errors = 0;  // made progress; reset the escalation counter
                continue;
            }

            std::this_thread::sleep_for(std::chrono::milliseconds(config_.runtime.idle_sleep_ms));
        } catch (const std::exception& exc) {
            // A ring-slot-too-small failure is a permanent config error (the slot
            // cannot hold a serialized collection): swallowing it would silently
            // drop every collection forever, so fail fast and let the operator fix it.
            if (std::string(exc.what()).find("slot is too small") != std::string::npos) {
                throw;
            }
            // A single bad collection (torn ring slot, decode/processing error) must
            // not kill the long-running processor: drop it and keep going.
            ++error_count;
            ++consecutive_errors;
            // Escalate a PERSISTENT failure (a deterministic config error drops every
            // collection forever): log it loudly and distinctly — not buried in the
            // every-100 throttle — so liveness-only supervision still surfaces it.
            if (consecutive_errors % 500 == 0) {
                std::cerr << "data_processor: " << consecutive_errors
                          << " consecutive failures — likely a permanent configuration error: "
                          << exc.what() << '\n';
            } else if (error_count % 100 == 1) {
                std::cerr << "data_processor: dropped collection after error (count="
                          << error_count << "): " << exc.what() << '\n';
            }
            // Back-off (floored at 1ms even if idle_sleep_ms==0) so a persistent error
            // cannot busy-spin a core or flood the log.
            std::this_thread::sleep_for(std::chrono::milliseconds(std::max<int>(1, config_.runtime.idle_sleep_ms)));
        }
    }
}

auto DataProcessor::process_collection(
    const ipc::PreprocessedCollection& preprocessed,
    std::span<const ipc::PreprocessedCollection> previous_collections,
    ProcessorInterface& processor,
    const ProcessingLiveConfig& live_config
) -> ipc::ResultCollection {
    const auto started_at = std::chrono::steady_clock::now();
    auto result = processor.process_collection(config_, preprocessed, previous_collections, live_config);
    const auto finished_at = std::chrono::steady_clock::now();
    result.processing_duration_ns = static_cast<std::uint64_t>(
        std::chrono::duration_cast<std::chrono::nanoseconds>(finished_at - started_at).count()
    );
    return result;
}

auto DataProcessor::resolve_processor(const ProcessingLiveConfig& live_config) -> ProcessorInterface& {
    const std::string requested_mode =
        live_config.processor_mode.empty() ? default_processor_mode_ : live_config.processor_mode;

    if (auto found = processors_.find(requested_mode); found != processors_.end()) {
        return *(found->second);
    }
    if (auto fallback = processors_.find(default_processor_mode_); fallback != processors_.end()) {
        return *(fallback->second);
    }
    return *(processors_.begin()->second);
}

auto DataProcessor::should_replay_entire_history(const ProcessingLiveConfig& live_config) const -> bool {
    const std::string requested_mode =
        live_config.processor_mode.empty() ? default_processor_mode_ : live_config.processor_mode;
    return requested_mode == "bscan";
}

auto DataProcessor::resolve_effective_live_config(const ProcessingLiveConfig& live_config) const
    -> ProcessingLiveConfig {
    if (live_config.ignore_socket_speed || locator_server_ == nullptr) {
        return live_config;
    }
    const auto socket_speed = locator_server_->latest_socket_speed();
    if (!socket_speed.has_value()) {
        return live_config;
    }
    ProcessingLiveConfig effective = live_config;
    effective.gpr_speed_m_s = static_cast<float>(*socket_speed);
    return effective;
}

auto DataProcessor::build_locator_filter(const ProcessingLiveConfig& live_config) const
    -> radar::locator::FilterParams {
    const std::string requested_mode =
        live_config.processor_mode.empty() ? default_processor_mode_ : live_config.processor_mode;

    radar::locator::FilterParams filter{};
    if (requested_mode == "legacy_gpr") {
        // Legacy GPR emits its objects unfiltered, so the socket applies the legacy
        // rule here: clip to the visible window and threshold on the pair count. The
        // GUI disables "draw top N" for legacy, so we skip it on the wire to match.
        filter.visible_bounds = radar::locator::VisibleBounds{
            .x_min = live_config.gpr_visible_x_min_m,
            .x_max = live_config.gpr_visible_x_max_m,
            .z_min = live_config.gpr_visible_z_min_m,
            .z_max = live_config.gpr_visible_z_max_m,
        };
        filter.min_score = live_config.legacy_gpr_min_visible_pair_count;
        filter.draw_limits.reset();
    }
    // Coherent BP already emits the FINAL visible object set from the processor
    // (window + N/M, no score threshold — matching Horns_motion_3libre.py), so the
    // socket forwards it verbatim. The default FilterParams passes everything through
    // (it only drops non-finite rows), keeping the filtering logic in one place.
    return filter;
}

void DataProcessor::publish_locator(
    const ipc::ResultCollection& collection,
    const ProcessingLiveConfig& live_config
) {
    if (locator_server_ == nullptr || !locator_server_->is_running()) {
        return;
    }
    locator_server_->publish(collection, build_locator_filter(live_config));
}

auto create_default_processors() -> ProcessorRegistry {
    ProcessorRegistry processors{};
    {
        auto processor = std::make_unique<PassThroughProcessor>();
        processors.emplace(processor->name(), std::move(processor));
    }
    {
        auto processor = std::make_unique<BScanProcessor>();
        processors.emplace(processor->name(), std::move(processor));
    }
    {
        auto processor = std::make_unique<GprProcessor>();
        processors.emplace(processor->name(), std::move(processor));
    }
    {
        auto processor = std::make_unique<LegacyGprProcessor>();
        processors.emplace(processor->name(), std::move(processor));
    }
    return processors;
}

}  // namespace radar::processing
