#pragma once

#include <atomic>
#include <memory>
#include <span>
#include <string>
#include <unordered_map>
#include <vector>

#include "locator/tcp_server.hpp"
#include "processor_interface.hpp"
#include "processing_live_config.hpp"
#include "run_config.hpp"
#include "shm_ring.hpp"

namespace radar::processing {

using ProcessorRegistry = std::unordered_map<std::string, std::unique_ptr<ProcessorInterface>>;

class DataProcessor {
  public:
    DataProcessor(
        const config::RunConfig& config,
        ipc::ShmRing& preprocessed_ring,
        ipc::ShmRing& results_ring,
        ProcessorRegistry processors,
        radar::locator::TcpServer* locator_server = nullptr
    );

    void run(const std::atomic<bool>& stop_requested);

  private:
    [[nodiscard]] auto process_collection(
        const ipc::PreprocessedCollection& preprocessed,
        std::span<const ipc::PreprocessedCollection> previous_collections,
        ProcessorInterface& processor,
        const ProcessingLiveConfig& live_config
    ) -> ipc::ResultCollection;

    [[nodiscard]] auto resolve_processor(const ProcessingLiveConfig& live_config) -> ProcessorInterface&;
    [[nodiscard]] auto should_replay_entire_history(const ProcessingLiveConfig& live_config) const -> bool;

    // Merge live config with the latest socket-supplied speed (if any and if
    // not suppressed by `ignore_socket_speed`). The returned config is what
    // actually drives processing for this tick.
    [[nodiscard]] auto resolve_effective_live_config(const ProcessingLiveConfig& live_config) const
        -> ProcessingLiveConfig;

    // Convert one processed collection into a locator filter spec, derived
    // from the live config and current processor mode.
    [[nodiscard]] auto build_locator_filter(const ProcessingLiveConfig& live_config) const
        -> radar::locator::FilterParams;

    void publish_locator(const ipc::ResultCollection& collection, const ProcessingLiveConfig& live_config);

    const config::RunConfig& config_;
    ipc::ShmRing& preprocessed_ring_;
    ipc::ShmRing& results_ring_;
    ProcessorRegistry processors_{};
    std::string default_processor_mode_{};
    ProcessingLiveConfigLoader live_config_loader_;
    radar::locator::TcpServer* locator_server_ = nullptr;
};

[[nodiscard]] auto create_default_processors() -> ProcessorRegistry;

}  // namespace radar::processing
